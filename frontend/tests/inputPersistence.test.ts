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
  assert.equal(saved[0].taskDraft.inspectionInterval,60)
  assert.equal(saved[0].algorithmDrafts.increment_001_ppe.inspectionSamples,15)
  assert.equal('snapshotInterval' in saved[0].taskDraft,false)
  assert.deepEqual(saved[0].roi,[0,0,1,1])
  for (const key of ['url','file','frameImage','status']) assert.equal(key in saved[0],false)
  assert.deepEqual(serializeInputs([], tasks), [])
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
