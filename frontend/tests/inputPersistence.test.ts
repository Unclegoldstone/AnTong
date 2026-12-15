import test from 'node:test'
import assert from 'node:assert/strict'
import { serializeInputs } from '../src/inputPersistence.ts'
import { api } from '../src/api.ts'
import { normalizeSettings, defaultDisplaySettings } from '../src/lib.ts'
import type { Source, TaskState } from '../src/types.ts'

test('仅保存输入源及增量配置，不保存画面、浏览器句柄和运行状态', () => {
  const source: Source = { id:'cam1', name:'大门', kind:'camera', location:'现场', online:true,
    streamUrl:'rtsp://user:secret@192.168.1.64:554/Streaming/Channels/102', url:'blob:temporary',
    incrementIds:['increment_001_ppe'], roi:[0,0,1,1] }
  const draft = normalizeSettings({incrementId:'increment_001_ppe',threshold:.25,sampleFps:25,duration:0,snapshotInterval:10})
  const tasks = {cam1:{draft,algorithmDrafts:{increment_001_ppe:draft},display:defaultDisplaySettings(),frameImage:'large-image',status:'running'}} as unknown as Record<string,TaskState>
  const saved = JSON.parse(JSON.stringify(serializeInputs([source], tasks)))
  assert.equal(saved[0].streamUrl, source.streamUrl)
  assert.equal(saved[0].collectTrainingData,false)
  assert.equal(saved[0].taskDraft.inspectionInterval,60)
  assert.equal(saved[0].algorithmDrafts.increment_001_ppe.inspectionSamples,15)
  assert.equal('snapshotInterval' in saved[0].taskDraft,false)
  assert.deepEqual(saved[0].roi,[0,0,1,1])
  for (const key of ['url','file','frameImage','status']) assert.equal(key in saved[0],false)
  assert.deepEqual(serializeInputs([], tasks), [])
})

test('每个输入源独立保存训练开关，采集数量和错误不写回配置', () => {
  const enabled: Source = { id:'gate', name:'入口', location:'车间', kind:'camera', online:true,
    collectTrainingData:true, recordViolations:false }
  const disabled = { ...enabled, id:'door', collectTrainingData:false, recordViolations:true }
  const draft = normalizeSettings({incrementId:'increment_001_ppe', threshold:.25, sampleFps:25, duration:0})
  const task = {draft, display:defaultDisplaySettings(), trainingCapture:{saved:15,error:'测试'}} as unknown as TaskState
  const saved = serializeInputs([enabled,disabled], {gate:task,door:task})
  assert.deepEqual(saved.map(s=>[s.collectTrainingData,s.recordViolations]),[[true,false],[false,true]])
  assert.equal(saved.some(s=>'trainingCapture' in s),false)
})

test('采集只随增量 1 分析请求生效，导出不采集', async t => {
  let body: Record<string, unknown> = {}
  t.mock.method(globalThis, 'fetch', async (_url: unknown, options: RequestInit) => {
    body=JSON.parse(options.body as string)
    return new Response(JSON.stringify({id:'task'}))
  })
  const base='http://localhost:8000'
  const input: Source = {id:'file-input', name:'录像', location:'现场', kind:'file', online:true,
    uploadedVideo:{id:'v',frames:10,duration_s:1,fps:10,width:640,height:480}, recordViolations:false}
  const ppe=normalizeSettings({incrementId:'increment_001_ppe',threshold:.25,sampleFps:25,duration:0})
  const fire={...ppe,incrementId:'increment_002_fire_smoke'}
  await api.start(base,input,ppe)
  assert.equal(body.collect_training_data,false)
  input.collectTrainingData=true
  await api.start(base,input,fire,[fire,ppe])
  assert.equal(body.collect_training_data,true)
  assert.equal(body.record_violations,false)
  await api.start(base,input,fire)
  assert.equal(body.collect_training_data,false)
  await api.exportVideo(base,input,ppe,[ppe],defaultDisplaySettings(),true)
  assert.equal(body.collect_training_data,undefined)
})

test('恢复的视频复用服务端上传ID，无需再次选择文件', async t => {
  let body: Record<string,unknown> = {}
  t.mock.method(globalThis,'fetch',async (_url: unknown, options: RequestInit) => {
    body=JSON.parse(options.body as string); return new Response(JSON.stringify({id:'task'}))
  })
  const source: Source = {id:'file-input',name:'video',location:'现场',kind:'file',online:true,
    uploadedVideo:{id:'abcdef1234567890abcdef1234567890',frames:10,duration_s:1,fps:10,width:640,height:480}}
  const prepared=await api.prepare('http://localhost:8000',source)
  assert.equal(prepared.id,source.uploadedVideo!.id)
  await api.start('http://localhost:8000',source,normalizeSettings({incrementId:'increment_001_ppe'}))
  assert.equal(body.source_id,source.uploadedVideo!.id)
})
