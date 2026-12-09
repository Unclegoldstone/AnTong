import test from 'node:test'
import assert from 'node:assert/strict'
import { api } from '../src/api.ts'
import type { Settings, Source } from '../src/types.ts'

const settings: Settings={incrementId:'increment_001_ppe',threshold:.25,sampleFps:25,duration:0,snapshotInterval:5}
const source:Source={id:'input-a',recordingCode:'camera_001',name:'入口',location:'本机',kind:'camera',deviceId:'test',online:true}

test('分析请求携带稳定源编号、保存开关和独立OCR区域',async t=>{
  let body:Record<string,unknown>={}
  t.mock.method(globalThis,'fetch',async (_url:unknown,options:RequestInit)=>{body=JSON.parse(options.body as string);return new Response(JSON.stringify({id:'task'}))})
  await api.start('http://127.0.0.1:8000',source,settings)
  assert.equal(body.source_code,'camera_001');assert.equal(body.source_name,'入口');assert.equal(body.record_violations,true)
  assert.deepEqual(body.ocr_roi,[0,0,1,.2]);assert.equal(body.input_roi,null)
  await api.start('http://127.0.0.1:8000',{...source,recordViolations:false,ocrRoi:[0,0,.8,.15]},settings)
  assert.equal(body.record_violations,false);assert.deepEqual(body.ocr_roi,[0,0,.8,.15])
})
test('审阅提交版本号和原始备注，筛选参数正确编码',async t=>{
  let target='',body:Record<string,unknown>={}
  t.mock.method(globalThis,'fetch',async (url:unknown,options:RequestInit)=>{target=String(url);if(options.body)body=JSON.parse(options.body as string);return new Response(JSON.stringify({items:[],total:0}))})
  await api.reviewViolation('http://127.0.0.1:8000','a'.repeat(32),'false_positive','反光 & 遮挡',2)
  assert.equal(body.revision,2);assert.equal(body.note,'反光 & 遮挡');assert.equal(body.status,'false_positive')
  await api.violations('http://127.0.0.1:8000',{source:'camera_001',date:'2026-10-20',increment:'increment_001_ppe',status:'pending',category:'no_safety_vest',page:2})
  const url=new URL(target);assert.equal(url.searchParams.get('category'),'no_safety_vest');assert.equal(url.searchParams.get('page'),'2')
})
