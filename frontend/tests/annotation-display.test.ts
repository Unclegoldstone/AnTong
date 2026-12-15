import test from 'node:test'
import assert from 'node:assert/strict'
import { annotationVisible, defaultDisplaySettings, normalizeDisplaySettings, annotationText } from '../src/lib.ts'

test('类别与总开关关闭所有标记，不影响其他类别和输入源',()=>{
  const a=defaultDisplaySettings(), b=defaultDisplaySettings()
  a.classes.danger_zone!.enabled=false
  for(const part of ['labels','boxes','confidence','ids','fills'] as const) {
    assert.equal(annotationVisible(a,'danger_zone',part),false)
    assert.equal(annotationVisible(a,'intrusion_person',part),true)
    assert.equal(annotationVisible(b,'danger_zone',part),true)
  }
  a.enabled=false
  assert.equal(annotationVisible(a,'intrusion_person','labels'),false)
})

test('文字、置信度、ID、框和填充可独立控制',()=>{
  const d=defaultDisplaySettings()
  d.labels=false;d.boxes=false
  assert.equal(annotationVisible(d,'danger_person','ids'),true)
  assert.equal(annotationVisible(d,'danger_person','confidence'),true)
  assert.equal(annotationVisible(d,'danger_zone','fills'),true)
  d.ids=false;d.confidence=false;d.fills=false
  assert.equal(annotationVisible(d,'danger_person','ids'),false)
  assert.equal(annotationVisible(d,'danger_person','confidence'),false)
  assert.equal(annotationVisible(d,'danger_zone','fills'),false)
})

test('复制旧显示配置时补齐新类别，修改时不影响来源',()=>{
  const original={lineWidth:3,labels:true,boxes:true,classes:{Person:{labels:false,boxes:true}}}
  const review=normalizeDisplaySettings(original)
  review.classes.Person!.boxes=false;review.enabled=false
  assert.equal(original.classes.Person.boxes,true)
  assert.equal(review.classes.danger_zone!.labels,true)
  assert.equal(review.lineWidth,3)
})

test('文字不再携带嵌入的轨迹ID或孤立置信度前缀',()=>{
  assert.equal(annotationText('明火 #12 · 已告警 · 置信度','12'),'明火 · 已告警')
  assert.equal(annotationText('明火 #12 · 已告警','1'),'明火 #12 · 已告警')
})
