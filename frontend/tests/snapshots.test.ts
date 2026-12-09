import test from 'node:test'
import assert from 'node:assert/strict'
import { refreshSnapshots } from '../src/snapshots.ts'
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
