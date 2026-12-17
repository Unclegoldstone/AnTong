import test from 'node:test'
import assert from 'node:assert/strict'
import { api, ApiError } from '../src/api.ts'
import { reviewChanged, reviewState, reviewSummary, toggleReview } from '../src/attireReview.ts'
import type { PersonReview, ReviewLabel, ViolationRecord } from '../src/types.ts'

const review = (...labels: ReviewLabel[]): PersonReview => ({
  labels, revision: 1, reviewed_at: '2026-12-17T10:00:00+08:00',
})

test('安全帽和安全服可同时选中，合规与违规互斥，取消选择不提交', () => {
  const both = toggleReview(['no_vest'], 'no_helmet')
  assert.deepEqual(both, ['no_helmet', 'no_vest'])
  assert.deepEqual(toggleReview(both, 'no_helmet'), ['no_vest'])
  assert.deepEqual(toggleReview(both, 'compliant'), ['compliant'])
  assert.deepEqual(toggleReview(['compliant'], 'no_vest'), ['no_vest'])
  assert.deepEqual(toggleReview(['compliant'], 'compliant'), [])
  assert.equal(reviewChanged([], null), false)
  assert.equal(reviewChanged(both, review('no_vest', 'no_helmet')), false)
  assert.equal(reviewChanged(['compliant'], review(...both)), true)
})

test('初筛单独标为待复核，人工复核两项均缺仍只计一人', () => {
  const record = { output: { annotations: [{}, {}] }, pending_people: 1,
    person_reviews: [null, review('compliant')] } as ViolationRecord
  assert.equal(reviewState(null), 'pending')
  assert.equal(reviewSummary(record), '待复核 1 / 2 人')
  record.pending_people = 0
  record.person_reviews = [review('no_helmet', 'no_vest'), review('compliant')]
  assert.equal(reviewSummary(record), '已复核 · 违规 1 人')
  record.person_reviews[0] = review('compliant')
  assert.equal(reviewSummary(record), '已复核 · 全部合规')
})

test('待复核筛选按页读取，按记录和人员序号提交标签及版本', async t => {
  let target = ''
  let options: RequestInit | undefined
  t.mock.method(globalThis, 'fetch', async (url: unknown, init: RequestInit) => {
    target = String(url)
    options = init
    return Response.json({ id: 'r1', pending_people: 2, pending_records: 1 })
  })
  const base = 'http://localhost:8000/'
  const page = await api.violations(base, { source:'', date:'', increment:'', category:'', page:2, pending_only:true })
  assert.equal(new URL(target).searchParams.get('pending_only'), 'true')
  assert.equal(page.pending_people, 2)
  assert.equal(page.pending_records, 1)
  const labels: ReviewLabel[] = ['no_helmet', 'no_vest']
  const updated = await api.reviewPerson(base, 'r1', 1, labels, 3)
  assert.equal(updated.id, 'r1')
  assert.equal(target, base + 'api/v1/violations/r1/people/1/review')
  assert.equal(options?.method, 'PUT')
  assert.deepEqual(JSON.parse(options?.body as string), { labels, revision: 3 })
})

test('多人复核冲突可由前端识别并刷新', async t => {
  t.mock.method(globalThis, 'fetch', async () => Response.json({detail:'已修改'}, {status:409}))
  await assert.rejects(api.reviewPerson('http://localhost:8000', 'r1', 0, ['compliant'], 0),
    error => error instanceof ApiError && error.status === 409)
})
