import test from 'node:test'
import assert from 'node:assert/strict'
import { restoreServerTask } from '../src/backgroundTasks.ts'
import type { ServerTask } from '../src/backgroundTasks.ts'
import { normalizeSettings, emptyStats } from '../src/lib.ts'
import { api, ApiError } from '../src/api.ts'
import type { Source, TaskState } from '../src/types.ts'

function fixture() {
  const source: Source = {id:'input-camera',name:'现场摄像头',kind:'camera',location:'现场',online:true,incrementIds:['increment_001_ppe']}
  const settings = normalizeSettings({incrementId:'increment_001_ppe',threshold:.3,sampleFps:10,duration:0,inspectionInterval:45,inspectionWindow:5,inspectionSamples:21,vestReview:'review'})
  const task: TaskState = {status:'idle',draft:settings,settings,stats:emptyStats(),elapsed:0,detections:[],logs:[],history:[]}
  const snapshot: ServerTask = {id:'existing-task',input_id:source.id,source_type:'camera',source_id:'network-test',
    background:true,paused:false,status:'running',settings,algorithms:[settings],outputs:[],last_output:null,
    processed_frames:120,total_frames:0,duration_s:0,elapsed:15,seek_seq:0,media_timestamp_ms:15000,media_frame_index:119,
    segment_index:1,segment_frames:120,segment_start_ms:0,cycle_index:1,cycle_frames:120,loop:false,violation_records:3}
  return {source,task,snapshot}
}

test('页面刷新后恢复后端已有任务及实际参数，沿用原任务ID', () => {
  const {source,task,snapshot} = fixture()
  restoreServerTask(task,source,snapshot)
  assert.equal(task.taskId,'existing-task')
  assert.equal(task.status,'running')
  assert.equal(task.background,true)
  assert.equal(task.settings.inspectionInterval,45)
  assert.equal(task.draft.inspectionWindow,5)
  assert.equal(task.draft.inspectionSamples,21)
  assert.equal(task.draft.vestReview,'review')
  assert.equal(task.stats.frames,120)
  assert.equal(task.violationRecords,3)
  assert.equal(task.resultMediaTime,15)
  assert.equal(task.streamConnected,false)
  assert.deepEqual(source.incrementIds,['increment_001_ppe'])
})

test('同一RTSP任务状态同步不清空画面，也不取消本地预览暂停', () => {
  const {source,task,snapshot} = fixture()
  restoreServerTask(task,source,snapshot)
  task.frameImage='latest-frame';task.playbackPaused=true;task.streamConnected=true
  restoreServerTask(task,source,{...snapshot,processed_frames:130})
  assert.equal(task.frameImage,'latest-frame')
  assert.equal(task.playbackPaused,true)
  assert.equal(task.streamConnected,true)
  assert.equal(task.stats.frames,130)
})

test('文件任务恢复后遵从后端暂停与定位状态，结束状态也可恢复', () => {
  const {source,task,snapshot} = fixture()
  source.kind='file'
  restoreServerTask(task,source,{...snapshot,source_type:'file',paused:true,seek_seq:2,segment_index:3,media_timestamp_ms:45000})
  assert.equal(task.playbackPaused,true)
  assert.equal(task.seekSerial,2)
  assert.equal(task.hasSeek,true)
  assert.equal(task.resultMediaTime,45)
  restoreServerTask(task,source,{...snapshot,source_type:'file',status:'finished',reason:'stopped'})
  assert.equal(task.status,'finished')
  assert.equal(task.completionReason,'stopped')
})

test('发现同输入源的新任务时清除旧画面和快照', () => {
  const {source,task,snapshot} = fixture()
  task.taskId='old-task';task.frameImage='old-frame'
  restoreServerTask(task,source,snapshot)
  assert.equal(task.taskId,'existing-task')
  assert.equal(task.frameImage,undefined)
  assert.deepEqual(task.snapshots,{})
})

test('任务发现只读取运行中任务，404保留状态码以识别后端丢失任务', async t => {
  const urls: string[]=[]
  t.mock.method(globalThis,'fetch',async (url: unknown) => {
    urls.push(String(url))
    return urls.length===1 ? new Response(JSON.stringify({items:[]})) : new Response(JSON.stringify({detail:'任务不存在'}),{status:404})
  })
  assert.deepEqual(await api.tasks('http://localhost:8000'),{items:[]})
  assert.equal(urls[0],'http://localhost:8000/api/v1/tasks?active_only=true')
  await assert.rejects(api.result('http://localhost:8000','missing'),(error:unknown)=>error instanceof ApiError && error.status===404)
})

test('停止请求等待当前推理完成时保留stopping，未收到请求时恢复可重试状态', () => {
  const {source,task,snapshot} = fixture()
  restoreServerTask(task,source,{...snapshot,stop_requested:true})
  assert.equal(task.status,'stopping')
  restoreServerTask(task,source,{...snapshot,stop_requested:false})
  assert.equal(task.status,'running')
})

test('刷新时保留用户配置的后端地址，损坏或非HTTP地址不恢复', async () => {
  const { readBackendConnection, connectionStorageKey } = await import('../src/backendConnection.ts')
  const storage = {getItem:(key:string) => key===connectionStorageKey ? JSON.stringify({mode:'api',baseUrl:'http://127.0.0.1:8001'}) : null}
  assert.deepEqual(readBackendConnection(storage),{mode:'api',baseUrl:'http://127.0.0.1:8001'})
  assert.equal(readBackendConnection({getItem:()=>'{broken'}),null)
  assert.equal(readBackendConnection({getItem:()=>JSON.stringify({mode:'api',baseUrl:'file:///tmp'})}),null)
})
