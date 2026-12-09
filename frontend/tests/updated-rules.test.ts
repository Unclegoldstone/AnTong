import test from 'node:test'
import assert from 'node:assert/strict'
import { normalizeSettings, validateSettings } from '../src/lib.ts'

test('新版火烟规则默认参数及独立阈值校验',()=>{
  const settings=normalizeSettings({incrementId:'increment_002_fire_smoke',threshold:.25,sampleFps:25,duration:0})
  assert.equal(settings.fireSmoke.fire_ratio,.4)
  assert.equal(settings.fireSmoke.smoke_confidence,.35)
  assert.equal(settings.fireSmoke.fire_fast_confidence,.5)
  assert.equal(validateSettings(settings),null)
  assert.match(validateSettings({...settings,fireSmoke:{...settings.fireSmoke,fire_fast_confidence:NaN}})!,/阈值/)
  assert.match(validateSettings({...settings,fireSmoke:{...settings.fireSmoke,smoke_confidence:0}})!,/阈值/)
})
