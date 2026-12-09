import test from 'node:test'
import assert from 'node:assert/strict'
import { api } from '../src/api.ts'
import { defaultSpeakerSettings, speakerIssue } from '../src/speakers.ts'
import type { Settings, Source } from '../src/types.ts'

test('默认关闭播报，启用须显式选择设备且不能空白文字', () => {
  assert.equal(defaultSpeakerSettings().enabled, false)
  assert.ok(speakerIssue(defaultSpeakerSettings({enabled:true})))
  assert.ok(speakerIssue(defaultSpeakerSettings({enabled:true,device_id:'a',helmet_text:'  '})))
  assert.equal(speakerIssue(defaultSpeakerSettings({enabled:true,device_id:'a'})),null)
})

test('暂停播报时任务强制关闭音频，保留设置供后续恢复', async t => {
  const settings: Settings={incrementId:'increment_001_ppe',threshold:.25,sampleFps:25,duration:0}
  const source: Source={id:'a',name:'入口',location:'现场',kind:'camera',online:true,speaker:defaultSpeakerSettings({enabled:true,device_id:'device-a',volume:30})}
  const bodies: Record<string,unknown>[]=[]
  t.mock.method(globalThis,'fetch',async (_url:unknown,options:RequestInit) => {
    bodies.push(JSON.parse(options.body as string));return new Response(JSON.stringify({id:'t'}))
  })
  await api.start('http://localhost:8000',source,settings)
  await api.start('http://localhost:8000',{...source,id:'b',speaker:defaultSpeakerSettings({enabled:true,device_id:'device-b',helmet_text:'B区域请戴帽'})},settings)
  assert.equal((bodies[0]!.speaker as Record<string,unknown>).enabled,false)
  assert.equal((bodies[1]!.speaker as Record<string,unknown>).enabled,false)
  assert.equal((bodies[0]!.speaker as Record<string,unknown>).device_id,'device-a')
  assert.equal((bodies[0]!.speaker as Record<string,unknown>).volume,30)
  assert.equal((bodies[1]!.speaker as Record<string,unknown>).device_id,'device-b')
  assert.equal((bodies[1]!.speaker as Record<string,unknown>).helmet_text,'B区域请戴帽')
  await api.testSpeaker('http://localhost:8000',source.speaker!,'测试 "文字" $()')
  assert.equal(bodies[2]!.text,'测试 "文字" $()')
})
