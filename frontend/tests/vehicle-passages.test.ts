import test from 'node:test'
import assert from 'node:assert/strict'
import { api } from '../src/api.ts'
import { normalizeSettings, validateSettings } from '../src/lib.ts'

test('旧标定默认全部抓拍，清理关闭，质量和天数必须在范围内', () => {
  const cfg = normalizeSettings({incrementId:'increment_004_vehicle_speed',threshold:.1,sampleFps:25,duration:0})
  const road = cfg.vehicleSpeed!
  road.points = [[0,1],[1,1],[1,0],[0,0]]
  assert.equal(road.captureMode,'all')
  assert.equal(road.imageQuality,90)
  assert.equal(road.autoCleanup,false)
  assert.equal(road.retentionDays,30)
  assert.equal(validateSettings(cfg),null)
  road.retentionDays=0
  assert.match(validateSettings(cfg)!,/保留天数/)
  road.retentionDays=30
  road.imageQuality=101
  assert.match(validateSettings(cfg)!,/图片质量/)
})

test('通行列表与 CSV 使用相同筛选，图片下载指向相同记录', async t => {
  const f = {source:'north_1',status:'normal',direction:'near_to_far',start:'2026-12-17T05:00',end:'2026-12-17T21:59'}
  const base = 'http://localhost:8000/'
  let target = ''
  t.mock.method(globalThis,'fetch',async (url: unknown) => {target=String(url);return new Response('{}')})
  await api.passages(base,f,2)
  assert.deepEqual(Object.fromEntries(new URL(target).searchParams),{...f,page:'2'})
  assert.deepEqual(Object.fromEntries(new URL(api.passageCsv(base,f)).searchParams),f)
  assert.equal(api.passageImage(base,'id',true),api.passageImage(base,'id')+'?download=true')
  assert.equal(api.passageImage(base,'id',false,'entry'),api.passageImage(base,'id')+'?gate=entry')
  assert.equal(api.passageImage(base,'id',true,'exit'),api.passageImage(base,'id')+'?gate=exit&download=true')
})
