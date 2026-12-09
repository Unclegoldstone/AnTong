import test from 'node:test'
import assert from 'node:assert/strict'
import { alarmTime, appendAlarms } from '../src/lib.ts'
import type { AlarmRecord } from '../src/types.ts'

const record: AlarmRecord={id:'task-s1-fire',kind:'fire',event_id:1,task_id:'task',camera_id:'a',increment_id:'increment_002_fire_smoke',frame_id:10,timestamp_ms:2000,first_detected_ms:0,source_type:'file',video_seconds:12.4,occurred_at:null,cycle_index:1,segment_index:1}
test('视频显示实际媒体秒数，监控显示北京时间',()=>{
  assert.equal(alarmTime(record),'第 12.40 秒')
  assert.match(alarmTime({...record,source_type:'camera',video_seconds:null,occurred_at:'2026-10-21T02:30:12+00:00'}),/2026\/10\/21 10:30:12/)
})
test('确认记录去重并保留跨片段同类别告警',()=>{
  const second={...record,id:'task-s2-fire',segment_index:2}
  const records=appendAlarms([record],[record,second,second])
  assert.equal(records.length,2)
  assert.equal(records[1]!.segment_index,2)
  assert.equal(appendAlarms(records,[]),records)
})

test('长期运行只缓存最近500条告警，完整历史由后端文件导出',()=>{
  const records=appendAlarms([],Array.from({length:600},(_,i)=>({...record,id:'alarm-'+i})))
  assert.equal(records.length,500)
  assert.equal(records[0]!.id,'alarm-100')
  assert.equal(records[499]!.id,'alarm-599')
})
