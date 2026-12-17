import test from 'node:test'
import assert from 'node:assert/strict'
import { api } from '../src/api.ts'
import { defaultDisplaySettings } from '../src/lib.ts'
import type { Settings, Source } from '../src/types.ts'

const settings: Settings={incrementId:'increment_001_ppe',threshold:.25,sampleFps:25,duration:0,snapshotInterval:5}
const source:Source={id:'input-a',recordingCode:'camera_001',name:'入口',location:'本机',kind:'camera',deviceId:'test',online:true}

test('分析请求携带稳定源编号、保存开关和独立OCR区域',async t=>{
  let body:Record<string,unknown>={}
  t.mock.method(globalThis,'fetch',async (_url:unknown,options:RequestInit)=>{body=JSON.parse(options.body as string);return new Response(JSON.stringify({id:'task'}))})
  await api.start('http://127.0.0.1:8000',source,settings)
  assert.equal(body.source_code,'camera_001');assert.equal(body.source_name,'入口');assert.equal(body.record_violations,true)
  assert.deepEqual(body.ocr_roi,[0,0,1,.2]);assert.equal(body.input_roi,null)
  assert.equal((body.settings as Settings).inspectionInterval,60)
  assert.equal('snapshotInterval' in (body.settings as Settings),false)
  assert.equal((body.algorithms as Settings[])[0]?.inspectionSamples,15)
  await api.start('http://127.0.0.1:8000',{...source,recordViolations:false,ocrRoi:[0,0,.8,.15]},settings)
  assert.equal(body.record_violations,false);assert.deepEqual(body.ocr_roi,[0,0,.8,.15])
})
test('完整视频导出沿用着装检测参数和输入源检测区',async t=>{
  let body:Record<string,unknown>={}
  t.mock.method(globalThis,'fetch',async (_url:unknown,options:RequestInit)=>{body=JSON.parse(options.body as string);return new Response(JSON.stringify({id:'export'}))})
  const ppe={...settings,inspectionInterval:30,inspectionWindow:4,inspectionSamples:32,vestReview:'review' as const}
  const video:Source={...source,kind:'file',roi:[.1,.1,.9,.9],uploadedVideo:{id:'video',frames:90,duration_s:3,fps:30,width:640,height:480}}
  await api.exportVideo('http://localhost:8000',video,ppe,[ppe],defaultDisplaySettings(),true)
  assert.deepEqual(body.input_roi,video.roi)
  assert.equal(body.source_name,video.name)
  assert.equal(body.source_code,video.recordingCode)
  assert.deepEqual(body.settings,(body.algorithms as Settings[])[0])
  const config=body.settings as Settings
  assert.equal('snapshotInterval' in config,false)
  assert.equal(config.inspectionInterval,30)
  assert.equal(config.inspectionWindow,4)
  assert.equal(config.inspectionSamples,32)
  assert.equal(config.vestReview,'review')
})
test('着装检测记录按输入源、执行日期、任务分页查询，独立定位全景及人员照片',async t=>{
  let target=''
  t.mock.method(globalThis,'fetch',async (url:unknown)=>{target=String(url);return new Response(JSON.stringify({items:[],total:0}))})
  const base='http://localhost:8000/'
  await api.inspections(base,{source:'camera_001',date:'2026-12-14',task_id:'test&task',page:2})
  const url=new URL(target)
  assert.equal(url.pathname,'/api/v1/violations/inspections')
  assert.deepEqual(Object.fromEntries(url.searchParams),{source:'camera_001',date:'2026-12-14',task_id:'test&task',page:'2',page_size:'30'})
  assert.equal(api.violationOverview(base,'rec'),base+'api/v1/violations/rec/overview')
  assert.equal(api.violationPerson(base,'rec',0),base+'api/v1/violations/rec/people/0')
})
test('按输入源和违规类别读取系统记录，截图按记录 ID 与对象序号定位', async t => {
  let target = ''
  t.mock.method(globalThis, 'fetch', async (url: unknown) => {
    target = String(url)
    return new Response(JSON.stringify({ items: [], total: 0 }))
  })
  const base = 'http://127.0.0.1:8000'
  await api.violations(base, { source: '入口 & 1', date: '2026-10-20', increment: 'increment_001_ppe', category: 'improper_attire', page: 2 })
  const url = new URL(target)
  assert.deepEqual(Object.fromEntries(url.searchParams), {
    source: '入口 & 1', date: '2026-10-20', increment: 'increment_001_ppe', category: 'improper_attire', page: '2',
  })
  assert.equal(api.violationImage(base, 'frame-A'), base + '/api/v1/violations/frame-A/image')
  assert.equal(api.violationPerson(base, 'frame-A', 1), base + '/api/v1/violations/frame-A/people/1')
})
