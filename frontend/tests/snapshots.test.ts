import test from 'node:test'
import assert from 'node:assert/strict'
import { inspectionView, refreshSnapshots } from '../src/snapshots.ts'
import type { FramePacket, IncrementOutput } from '../src/types.ts'
function output(id: string, frame: number, sampled: boolean): IncrementOutput {
  return { increment_id:id,task_id:'task',camera_id:'source',frame_id:frame,timestamp_ms:frame*40,status:'success',sampled,
    statistics:[{key:'person',name:'人数',value:frame,unit:'人',scope:'current_frame'}],
    annotations:[{type:'bbox',id:'a',coordinates:[.1,.2,.3,.4],label:'人员',class_name:'Person',confidence:.9,level:'info',target_id:null}] }
}
function packet(outputs: IncrementOutput[], time=0): FramePacket {
  return {type:'frame',task_id:'task',frame_id:outputs[0]!.frame_id,timestamp_ms:time,media_timestamp_ms:time,
    processed_frames:1,total_frames:20,duration_s:1,width:1280,height:720,processing_ms:1,updated_at:'2026-10-22T10:00:00+08:00',
    image_mime:'image/jpeg',image_base64:'data',output:outputs[0]!,outputs}
}
test('采样中、样本不足不生成新快照，后台恢复后仅显示有对应图的结果',()=>{
  const first=output('increment_001_ppe',1,false)
  first.inspection={status:'collecting',collected:1,expected:15}
  first.statistics=[]
  const pending=inspectionView(first)
  assert.match(pending.caption,/1\/15/)
  assert.deepEqual(pending.statistics,[])
  const complete=output('increment_001_ppe',70,true)
  complete.inspection={status:'completed',collected:15,expected:15}
  complete.sample_timestamp_ms=2800
  const images=refreshSnapshots(undefined,packet([complete]),'proof')
  const last=images.increment_001_ppe!
  const incomplete={...first,inspection:{...first.inspection,status:'incomplete' as const}}
  const retry=refreshSnapshots(images,packet([incomplete]),'partial')
  assert.equal(retry.increment_001_ppe,last)
  assert.match(inspectionView(incomplete,last).caption,/未完成/)
  assert.equal(inspectionView(first,last,'finished').statistics,last.output.statistics)
  const resumed=inspectionView({...complete,sample_timestamp_ms:62800},last)
  assert.equal(resumed.snapshot,undefined)
  assert.equal(resumed.statistics,complete.statistics)
})
test('增量1完成着装检测时保留证据不足人员的合规绿框及原始穿戴证据',()=>{
  const frame=output('increment_001_ppe',8,true)
  frame.inspection={status:'completed',collected:8,expected:15}
  frame.statistics=Object.entries({total_people:1, compliant:1, improper_attire:0, no_helmet:0, no_vest:0, both_missing:0})
    .map(([key,value])=>({key,name:key,value,unit:'人',scope:'current_frame' as const}))
  frame.annotations=[{type:'bbox',id:'a',coordinates:[.1,.2,.3,.4],class_name:'compliant_attire',
    label:'',level:'normal',color:'#16a34a',target_id:null,confidence:0,attributes:{helmet:true,vest:null}}]
  const saved=refreshSnapshots({},packet([frame]),'inspection').increment_001_ppe!
  const view=inspectionView(frame,saved)
  assert.deepEqual(view.snapshot?.output.annotations,frame.annotations)
  assert.deepEqual(view.statistics,frame.statistics)
})

test('前端区分等待首次检测、初次结果和下一次检测',()=>{
  const frame=output('increment_001_ppe',1,false)
  frame.inspection={status:'waiting',collected:0,expected:15}
  frame.statistics=[]
  assert.equal(inspectionView(frame).caption,'等待首次检测')
  const complete=output('increment_001_ppe',8,true)
  complete.inspection={status:'completed',collected:8,expected:15}
  const last=refreshSnapshots({},packet([complete]),'proof').increment_001_ppe!
  assert.match(inspectionView(complete,last).caption,/检测完成 · 8\/15 帧/)
  assert.equal(inspectionView(frame,last).caption,'等待下次检测')
  assert.equal(inspectionView(frame,last,'finished').caption,'')
  // 采到 14 帧但缺少窗口最后一个时段。前端按后端结论保留上一次完成的结果。
  const missingEnd={...frame,inspection:{status:'incomplete' as const,collected:14,expected:15}}
  const incomplete=inspectionView(missingEnd,last)
  assert.match(incomplete.caption,/检测未完成 · 14\/15 帧/)
  assert.equal(incomplete.snapshot,last)
  assert.deepEqual(incomplete.statistics,last.output.statistics)
})
test('非采样帧保留上张图片、时间和统计，下一次真实采样才替换',()=>{
  const a=refreshSnapshots(undefined,packet([output('ppe',0,true)],0),'image0')
  const b=refreshSnapshots(a,packet([output('ppe',1,false)],40),'image1')
  assert.equal(b.ppe,a.ppe);assert.equal(b.ppe!.image,'image0');assert.equal(b.ppe!.mediaTime,0)
  const c=refreshSnapshots(b,packet([output('ppe',125,true)],5000),'image125')
  assert.equal(c.ppe!.image,'image125');assert.equal(c.ppe!.mediaTime,5);assert.equal(a.ppe!.image,'image0')
})
test('多个增量和输入源独立刷新，零目标采样也替换旧图',()=>{
  const a=refreshSnapshots(undefined,packet([output('ppe',0,true),output('fire',0,true)]),'both')
  const b=refreshSnapshots(a,packet([output('ppe',1,false),output('fire',1,true)]),'fire-only')
  assert.equal(b.ppe!.image,'both');assert.equal(b.fire!.image,'fire-only')
  const other=refreshSnapshots(undefined,packet([output('ppe',2,true)]),'other-source')
  assert.equal(other.ppe!.image,'other-source');assert.equal(b.ppe!.image,'both')
  const empty=output('ppe',3,true);empty.annotations=[];empty.statistics[0]!.value=0
  const cleared=refreshSnapshots(b,packet([empty]),'empty-frame')
  assert.equal(cleared.ppe!.output.annotations.length,0);assert.equal(cleared.ppe!.output.statistics[0]!.value,0)
})
test('快照复制统计与标记，后续输出修改不污染已保存快照',()=>{
  const original=output('ppe',0,true)
  const result=refreshSnapshots(undefined,packet([original]),'image')
  original.annotations[0]!.coordinates[0]=.8;original.statistics[0]!.value=99
  assert.equal(result.ppe!.output.annotations[0]!.coordinates[0],.1)
  assert.equal(result.ppe!.output.statistics[0]!.value,0)
})
test('跳过完成帧后使用服务器补发的着装检测画面，循环重播时清除', () => {
  const done = output('increment_001_ppe', 70, true)
  done.inspection = { status:'completed', collected:15, expected:15 }
  done.sample_media_timestamp_ms = 2800
  const next = { ...done, sampled:false, frame_id:72, annotations:[] }
  const pending = packet([next], 2880)
  pending.inspection_snapshot = { width:640, height:480, image_base64:'proof', output:done }
  const saved = refreshSnapshots({}, pending, 'current')
  assert.equal(saved.increment_001_ppe?.image, 'data:image/jpeg;base64,proof')
  assert.equal(saved.increment_001_ppe?.mediaTime, 2.8)
  assert.equal(saved.increment_001_ppe?.output.frame_id, 70)
  assert.deepEqual(refreshSnapshots(saved,{...packet([next]),cycle_index:2},'new'), {})
})
