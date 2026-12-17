import test from 'node:test'
import assert from 'node:assert/strict'
import { primaryCount, annotationOptions, normalizeDisplaySettings, annotationVisible } from '../src/lib.ts'
import { restoreServerTask } from '../src/backgroundTasks.ts'
import type { ServerTask } from '../src/backgroundTasks.ts'
import type { InspectionCounts, Source, TaskState } from '../src/types.ts'
import { emptyStats, normalizeSettings, statsCsv } from '../src/lib.ts'

test('着装检测只分合规和违规，违规明细不重复计入人数',()=>{
  const counts: InspectionCounts = {total_people:7, compliant:5, improper_attire:2, no_helmet:1, no_vest:2, both_missing:1}
  const metrics = Object.entries(counts)
    .map(([key,value])=>({key,name:key,value,unit:'人',scope:'current_frame' as const}))
  assert.equal(primaryCount(metrics,'increment_001_ppe'),2)
  assert.equal(primaryCount(metrics.filter(m=>m.key!=='improper_attire'),'increment_001_ppe'),0)
  const source:Source={id:'in1',name:'输入源',kind:'camera',location:'现场',online:true}
  const csv=statsCsv(source,'增量1',{...emptyStats(),current:2},'后端结果',metrics)
  assert.match(csv,/本次检测违规人数/)
  assert.match(csv,/compliant（人 \/ 本次检测）/)
  assert.match(csv,/improper_attire（人 \/ 本次检测）/)
  assert.doesNotMatch(csv,/当前帧|unknown|待确认/)
})
test('增量1主要计数只使用不规范着装人数，不把旧单项指标相加',()=>{
  const metrics=[{key:'improper_attire',name:'不规范着装人数',value:2,unit:'人',scope:'current_frame' as const},
    {key:'no_hardhat',name:'历史单项',value:9,unit:'人',scope:'current_frame' as const}]
  assert.equal(primaryCount(metrics,'increment_001_ppe'),2)
  assert.equal(primaryCount(metrics.slice(1),'increment_001_ppe'),0)
})

test('增量1按人员区分着装标记，兼容旧显示配置',()=>{
  assert.deepEqual(annotationOptions(['increment_001_ppe']),[
    {key:'improper_attire',name:'不规范着装人员'}, {key:'compliant_attire',name:'规范着装人员'},
  ])
  assert.ok(!annotationOptions(['increment_002_fire_smoke']).some(item=>item.key==='compliant_attire'))
  assert.deepEqual(annotationOptions(undefined,['Person','Hardhat','Person']).map(item=>item.key),['Person','Hardhat'])
  const old=normalizeDisplaySettings({lineWidth:2,labels:true,boxes:true,classes:{Person:{labels:false,boxes:false}}})
  assert.equal(annotationVisible(old,'improper_attire','boxes'),true)
  assert.equal(annotationVisible(old,'improper_attire','labels'),true)
  assert.equal(annotationVisible(old,'compliant_attire','boxes'),true)
})

test('绿框开关不影响违规标记，始终不显示标签、ID 或置信度',()=>{
  const config=normalizeDisplaySettings()
  config.classes.compliant_attire!.labels=true
  for (const part of ['labels','ids','confidence','fills'] as const) {
    assert.equal(annotationVisible(config,'compliant_attire',part),false)
    assert.equal(annotationVisible(undefined,'compliant_attire',part),false)
  }
  config.classes.compliant_attire!.boxes=false
  const saved=normalizeDisplaySettings(JSON.parse(JSON.stringify(config)))
  assert.equal(annotationVisible(saved,'compliant_attire','boxes'),false)
  assert.equal(annotationVisible(saved,'improper_attire','boxes'),true)
  assert.equal(annotationVisible(saved,'improper_attire','labels'),true)
  config.classes.compliant_attire!.boxes=true
  config.boxes=false
  assert.equal(annotationVisible(config,'compliant_attire','boxes'),false)
  config.boxes=true
  config.enabled=false
  assert.equal(annotationVisible(config,'compliant_attire','boxes'),false)
})

test('后台任务恢复使用新的不规范着装计数',()=>{
  const settings=normalizeSettings({incrementId:'increment_001_ppe',threshold:.25,sampleFps:10,duration:0})
  const task:TaskState={draft:settings,settings,status:'idle',elapsed:0,stats:emptyStats(),detections:[],logs:[],history:[]}
  const source:Source={id:'input1',name:'摄像头',kind:'camera',location:'现场',online:true}
  const output={increment_id:'increment_001_ppe',task_id:'task1',camera_id:'input1',frame_id:0,timestamp_ms:0,status:'success' as const,
    statistics:[{key:'improper_attire',name:'不规范着装人数',value:3,unit:'人',scope:'current_frame' as const}],annotations:[]}
  const snapshot={id:'task1',input_id:source.id,source_type:'camera',source_id:'network',background:true,paused:false,status:'running',
    settings,algorithms:[settings],outputs:[output],last_output:output,processed_frames:10,total_frames:0,duration_s:0,elapsed:1,
    seek_seq:0,media_timestamp_ms:1000,media_frame_index:0,segment_index:1,segment_frames:10,segment_start_ms:0,cycle_index:1,cycle_frames:10,loop:false} as ServerTask
  restoreServerTask(task,source,snapshot)
  assert.equal(task.stats.current,3)
  assert.equal(task.output?.statistics.length,1)
})
