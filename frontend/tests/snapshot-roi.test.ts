import test from 'node:test'
import assert from 'node:assert/strict'
import { normalizeSettings, validateSettings, normalizedRect, annotationClasses } from '../src/lib.ts'

test('快照默认5秒，可设为逐帧，拒绝非法间隔',()=>{
  const config=normalizeSettings({incrementId:'increment_001_ppe',threshold:.25,sampleFps:25,duration:0})
  assert.equal(config.snapshotInterval,5)
  assert.equal(validateSettings({...config,snapshotInterval:0}),null)
  assert.match(validateSettings({...config,snapshotInterval:NaN})!,/快照/)
  assert.match(validateSettings({...config,snapshotInterval:-1})!,/快照/)
  assert.equal(annotationClasses.some(c=>c.key==='Safety Vest'),true)
})
test('ROI矩形可反向绘制，配置对象之间独立',()=>{
  const first=normalizeSettings({incrementId:'increment_001_ppe',threshold:.25,sampleFps:25,duration:0,roi:normalizedRect(.8,.8,.2,.2)})
  const second=normalizeSettings({incrementId:'increment_001_ppe',threshold:.25,sampleFps:25,duration:0})
  assert.deepEqual(first.roi,[.2,.2,.8,.8]); assert.equal(second.roi,undefined)
})
