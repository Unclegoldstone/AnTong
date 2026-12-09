import test from 'node:test'
import assert from 'node:assert/strict'
import { normalizeSettings, validateSettings, defaultDisplaySettings, annotationVisible } from '../src/lib.ts'

test('火烟确认参数独立并拒绝无效窗口、比例和非有限数', () => {
  const a=normalizeSettings({incrementId:'increment_002_fire_smoke',threshold:.35,sampleFps:25,duration:0})
  const b=normalizeSettings(a)
  b.fireSmoke.fire_window=5
  assert.equal(a.fireSmoke.fire_window,2)
  assert.equal(validateSettings(a),null)
  assert.match(validateSettings({...a,fireSmoke:{...a.fireSmoke,interval:1,fire_window:.2}})!,/火烟/)
  assert.match(validateSettings({...a,fireSmoke:{...a.fireSmoke,smoke_ratio:NaN}})!,/火烟/)
})

test('明火和烟雾的标签与框分别设置', () => {
  const display=defaultDisplaySettings()
  display.classes.fire!.labels=false
  assert.equal(annotationVisible(display,'fire','labels'),false)
  assert.equal(annotationVisible(display,'fire','boxes'),true)
  assert.equal(annotationVisible(display,'smoke','labels'),true)
})
