import test from 'node:test'
import assert from 'node:assert/strict'
import { normalizeSettings, validateSettings, normalizedRect, annotationClasses } from '../src/lib.ts'

const defaults=normalizeSettings({incrementId:'increment_001_ppe',threshold:.25,sampleFps:25,duration:0})
test('每分钟检测一次，3 秒采样 15 帧，旧版逐帧开关自动迁移',()=>{
  const config=normalizeSettings({incrementId:'increment_001_ppe',threshold:.25,sampleFps:25,duration:0,snapshotInterval:0})
  assert.equal(config.inspectionInterval,60)
  assert.equal(config.inspectionWindow,3)
  assert.equal(config.inspectionSamples,15)
  assert.equal(config.vestReview,'auto')
  assert.equal('snapshotInterval' in config,false)
  assert.deepEqual(config,defaults)
  assert.equal(validateSettings(config),null)
  assert.equal(annotationClasses.some(c=>c.key==='Safety Vest'),true)
})
test('周期、窗口、帧数、采样频率与复核方式联动校验',()=>{
  for(const inspectionInterval of [2,3601,NaN]) assert.match(validateSettings({...defaults,inspectionInterval})!,/周期/)
  for(const inspectionWindow of [.9,16,NaN]) assert.match(validateSettings({...defaults,inspectionWindow})!,/窗口/)
  for(const inspectionSamples of [7,8.5,61,NaN]) assert.match(validateSettings({...defaults,inspectionSamples})!,/帧数/)
  assert.match(validateSettings({...defaults,inspectionInterval:3,inspectionWindow:4})!,/不能小于/)
  assert.match(validateSettings({...defaults,inspectionWindow:2,inspectionSamples:31})!,/频率/)
  assert.match(validateSettings({...defaults,vestReview:'invalid' as 'base'})!,/复核/)
  assert.equal(validateSettings({...defaults,inspectionInterval:3,inspectionWindow:1,inspectionSamples:8,vestReview:'base'}),null)
  assert.equal(validateSettings({...defaults,inspectionInterval:4,inspectionWindow:4,inspectionSamples:60,vestReview:'review'}),null)
  assert.equal(validateSettings({...defaults,inspectionInterval:3600,inspectionWindow:15,inspectionSamples:60}),null)
  assert.equal(validateSettings({...defaults,incrementId:'increment_002_fire_smoke',inspectionInterval:0}),null)
})
test('ROI矩形可反向绘制，配置对象之间独立',()=>{
  const first=normalizeSettings({incrementId:'increment_001_ppe',threshold:.25,sampleFps:25,duration:0,roi:normalizedRect(.8,.8,.2,.2)})
  const second=normalizeSettings({incrementId:'increment_001_ppe',threshold:.25,sampleFps:25,duration:0})
  assert.deepEqual(first.roi,[.2,.2,.8,.8]); assert.equal(second.roi,undefined)
})
