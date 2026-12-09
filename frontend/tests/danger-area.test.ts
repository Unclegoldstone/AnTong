import test from 'node:test'
import assert from 'node:assert/strict'
import { dangerPolygonIssue, normalizeSettings, validateSettings, primaryCount } from '../src/lib.ts'

test('危险区支持凹多边形，拒绝自交、重复顶点和零面积', () => {
  assert.equal(dangerPolygonIssue([[0,0],[1,0],[.5,.5],[1,1],[0,1]]),null)
  assert.match(dangerPolygonIssue([[0,0],[1,1],[1,0],[0,1]])!,/自交/)
  assert.ok(dangerPolygonIssue([[0,0],[1,0],[0,0]]))
  assert.ok(dangerPolygonIssue([[0,0],[.5,0],[1,0]]))
})

test('增量3要求独立危险区，矩形ROI不能替代多边形', () => {
  const a=normalizeSettings({incrementId:'increment_003_danger_area',threshold:.2,sampleFps:25,duration:0,roi:[0,0,1,1]})
  const b=normalizeSettings({...a,dangerArea:undefined})
  assert.match(validateSettings(a,true)!,/危险区/)
  a.dangerArea.regions.push({name:'入口',points:[[0,0],[1,0],[1,1],[0,1]]})
  assert.equal(validateSettings(a,true),null)
  assert.equal(b.dangerArea.regions.length,0)
  assert.equal(primaryCount([{key:'intrusion_person',value:2,name:'入侵人数',unit:'人',scope:'current_frame'}],a.incrementId),2)
})
