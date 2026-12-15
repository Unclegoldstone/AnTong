import test from 'node:test'
import assert from 'node:assert/strict'
import { restoreServerTask, staleAnalysisFrame, taskRecovery, taskStatusLabel, updateTrainingCapture } from '../src/backgroundTasks.ts'
import type { ServerTask } from '../src/backgroundTasks.ts'
import { defaultDisplaySettings, normalizeSettings, emptyStats } from '../src/lib.ts'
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

test('重连时恢复采集统计，旧帧不回退写入进度，切换任务清除前次结果', () => {
  const {source,task,snapshot} = fixture()
  const first = {enabled:true,stopped:false,saved:8,pending:2,dropped:0,bytes:800,error:null}
  restoreServerTask(task,source,{...snapshot, training_capture:first})
  assert.deepEqual(task.trainingCapture,first)
  const drained = {...first,saved:10,pending:0,bytes:1000}
  updateTrainingCapture(task,drained)
  updateTrainingCapture(task,first)
  assert.deepEqual(task.trainingCapture,drained)
  const halted = {...drained,stopped:true,dropped:1,error:'可用空间不足'}
  restoreServerTask(task,source,{...snapshot,training_capture:halted})
  updateTrainingCapture(task,drained)
  assert.equal(task.status,'running')
  assert.deepEqual(task.trainingCapture,halted)
  restoreServerTask(task,source,{...snapshot,status:'finished',training_capture:halted})
  assert.equal(task.trainingCapture?.saved,10)
  restoreServerTask(task,source,{...snapshot,id:'next'})
  assert.equal(task.trainingCapture,undefined)
})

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

test('摄像头断流与结果订阅中断分别显示，恢复后保留原任务和统计', () => {
  const { source, task, snapshot } = fixture()
  restoreServerTask(task, source, { ...snapshot, reconnect_attempt: 3 })
  assert.equal(task.status, 'running')
  assert.equal(taskStatusLabel(task), '结果重连中')
  task.streamConnected = true
  assert.equal(taskStatusLabel(task), '摄像头重连中')
  assert.equal(task.reconnectAttempt, 3)
  assert.equal(task.violationRecords, 3)
  restoreServerTask(task, source, { ...snapshot, reconnect_attempt: 0, processed_frames: 121 })
  assert.equal(task.taskId, snapshot.id)
  assert.equal(taskStatusLabel(task), '分析中')
  assert.equal(task.stats.frames, 121)
  restoreServerTask(task, source, { ...snapshot, reconnect_attempt: 1, stop_requested: true })
  assert.equal(taskStatusLabel(task), '正在停止')
  assert.equal(task.reconnectAttempt, 0)
})

test('断流前的旧画面和异步解码中的旧帧不能在新片段回显', () => {
  const { source, task, snapshot } = fixture()
  restoreServerTask(task, source, snapshot)
  task.streamConnected = true
  task.frameImage = 'old frame'
  task.detections = [{ id: 'old box' } as TaskState['detections'][number]]
  task.history = [1, 2]
  restoreServerTask(task, source, { ...snapshot, reconnect_attempt: 1 })
  assert.equal(task.frameImage, undefined)
  assert.deepEqual(task.detections, [])
  assert.deepEqual(task.history, [1, 2])
  assert.ok(staleAnalysisFrame(task, 1))
  restoreServerTask(task, source, { ...snapshot, reconnect_attempt: 0, segment_index: 2 })
  assert.equal(task.frameImage, undefined)
  assert.ok(staleAnalysisFrame(task, 1))
  assert.equal(staleAnalysisFrame(task, 2), false)
  assert.equal(task.violationRecords, 3)
})

test('重新订阅或错过断流通知时不把同一任务的缓存帧当作实时画面', () => {
  const { source, task, snapshot } = fixture()
  restoreServerTask(task, source, snapshot)
  task.frameImage = 'before viewer disconnect'
  assert.ok(staleAnalysisFrame(task, 1))
  restoreServerTask(task, source, snapshot)
  assert.equal(task.frameImage, undefined)
  task.streamConnected = true
  task.frameImage = 'before camera disconnect'
  restoreServerTask(task, source, { ...snapshot, segment_index: 2 })
  assert.equal(task.frameImage, undefined)
})

test('任务重试显示原因与间隔，原任务恢复后不再显示旧帧或故障提示', () => {
  const { source, task, snapshot } = fixture()
  restoreServerTask(task, source, snapshot)
  task.streamConnected = true
  task.frameImage = 'old frame'
  task.history = [1, 2, 3]
  const failure = { ...snapshot, task_retry_attempt: 2, task_retry_delay_s: 4, task_retry_error: '模型推理失败' }
  restoreServerTask(task, source, failure)
  assert.equal(taskStatusLabel(task), '任务重试中')
  assert.equal(task.status, 'running')
  assert.deepEqual(task.taskRetry, { attempt: 2, delaySeconds: 4, error: '模型推理失败' })
  assert.equal(task.taskId, snapshot.id)
  assert.equal(task.frameImage, undefined)
  assert.ok(staleAnalysisFrame(task, 1))
  assert.equal(task.error, undefined)
  restoreServerTask(task, source, { ...failure, reconnect_attempt: 1 })
  assert.equal(taskRecovery(task), 'camera')
  task.streamConnected = false
  assert.equal(taskRecovery(task), 'results')
  task.streamConnected = true
  restoreServerTask(task, source, { ...snapshot, task_retry_attempt: 0, segment_index: 2 })
  assert.equal(task.taskRetry, undefined)
  assert.equal(taskStatusLabel(task), '分析中')
  assert.equal(task.violationRecords, 3)
  assert.deepEqual(task.history, [1, 2, 3])
  assert.ok(staleAnalysisFrame(task, 1))
  assert.equal(staleAnalysisFrame(task, 2), false)
})

test('文件任务重试保留暂停及进度，自动分段不视为用户跳转', () => {
  const { source, task, snapshot } = fixture()
  source.kind = 'file'
  const file: ServerTask = { ...snapshot, source_type: 'file', duration_s: 180, paused: true }
  restoreServerTask(task, source, file)
  task.streamConnected = true
  task.frameImage = 'interrupted'
  restoreServerTask(task, source, { ...file, task_retry_attempt: 1 })
  assert.equal(taskStatusLabel(task), '任务重试中')
  assert.equal(task.playbackPaused, true)
  assert.equal(task.resultMediaTime, 15)
  assert.equal(task.frameImage, undefined)
  assert.ok(staleAnalysisFrame(task, 1))
  restoreServerTask(task, source, { ...file, paused: false, segment_index: 2 })
  assert.equal(task.hasSeek, false)
  assert.ok(staleAnalysisFrame(task, 1))
  assert.equal(staleAnalysisFrame(task, 2), false)
  assert.equal(taskStatusLabel(task), '分析中')
})

test('本机摄像头收到任务重试和恢复通知时不覆盖标记与算法配置', () => {
  const { source, task, snapshot } = fixture()
  source.deviceId = 'local-test'
  const local = { ...snapshot, background: false, source_id: 'local-test' }
  restoreServerTask(task, source, local)
  task.streamConnected = true
  task.display = defaultDisplaySettings()
  task.display.classes.compliant_attire!.boxes = false
  const originalDraft = task.draft
  restoreServerTask(task, source, { ...local, task_retry_attempt: 1 })
  assert.equal(taskStatusLabel(task), '任务重试中')
  assert.equal(task.background, false)
  assert.ok(staleAnalysisFrame(task, 1))
  restoreServerTask(task, source, { ...local, segment_index: 2 })
  assert.equal(taskStatusLabel(task), '分析中')
  assert.equal(task.display.classes.compliant_attire!.boxes, false)
  assert.equal(task.draft, originalDraft)
  assert.equal(staleAnalysisFrame(task, 2), false)
})

test('停止、结束及不可恢复的实际错误优先于过期的重试信息', () => {
  const { source, task, snapshot } = fixture()
  const retry = { ...snapshot, task_retry_attempt: 3, task_retry_error: '推理失败' }
  restoreServerTask(task, source, retry)
  task.streamConnected = true
  assert.equal(taskStatusLabel(task), '任务重试中')
  restoreServerTask(task, source, { ...retry, stop_requested: true })
  assert.equal(taskStatusLabel(task), '正在停止')
  assert.equal(task.taskRetry, undefined)
  restoreServerTask(task, source, { ...retry, status: 'finished', reason: 'stopped' })
  assert.equal(taskStatusLabel(task), '已停止')
  assert.equal(task.taskRetry, undefined)
  restoreServerTask(task, source, { ...retry, status: 'error', error: '任务已终止' })
  assert.equal(taskStatusLabel(task), '任务异常')
  assert.equal(task.error, '任务已终止')
  assert.equal(task.taskRetry, undefined)
})
