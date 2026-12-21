import test from 'node:test'
import assert from 'node:assert/strict'
import { api, ApiError } from '../src/api.ts'
import { flushReviewEdits, type ReviewEdit, reviewShortcut, reviewChanged, reviewState, reviewSummary, toggleReview } from '../src/attireReview.ts'
import type { PersonReview, ReviewLabel, ViolationRecord } from '../src/types.ts'

const review = (...labels: ReviewLabel[]): PersonReview => ({
  labels, revision: 1, reviewed_at: '2026-12-17T10:00:00+08:00',
})

test('上下键仅响应普通按键，保留下拉框和输入框自己的键盘操作', () => {
  const down = { key: 'ArrowDown' }
  assert.equal(reviewShortcut(down as KeyboardEvent), 'next_pending')
  assert.equal(reviewShortcut({ key: 'ArrowUp' } as KeyboardEvent), 'previous_reviewed')
  for (const extra of [{ key: 'Enter' }, { ctrlKey: true }, { metaKey: true }, { altKey: true }, { shiftKey: true },
    { isComposing: true }, { defaultPrevented: true }, { target: { isContentEditable: true } },
    { target: { closest: () => ({ tagName: 'SELECT' }) } }]) {
    assert.equal(reviewShortcut({ ...down, ...extra } as KeyboardEvent), undefined)
  }
})

test('快捷键使用当前记录 ID 和筛选条件，回看已复核记录不依赖左侧可见行', async t => {
  let target = ''
  t.mock.method(globalThis, 'fetch', async (url: unknown) => {
    target = String(url)
    return Response.json({ items: [], total: 0, page: 1, selected: { id: 'reviewed' } })
  })
  const base = 'http://localhost:8000/'
  const filters = { source: 'C06', date: '2026-12-15', increment: '', category: 'improper_attire',
    pending_only: true, page: 2, anchor_id: 'saved', move: 'previous_reviewed' as const }
  const result = await api.violations(base, filters)
  assert.equal(result.selected?.id, 'reviewed')
  assert.deepEqual(Object.fromEntries(new URL(target).searchParams), { ...filters, page: '2', pending_only: 'true' })
  const history = { source: 'C24', date: '2026-12-16', task_id: 'a & b' }
  await api.inspectionNeighbor(base, history, 'current', 'next_pending')
  assert.equal(new URL(target).pathname, '/api/v1/violations/inspections/neighbor')
  assert.deepEqual(Object.fromEntries(new URL(target).searchParams), { ...history, anchor_id: 'current', move: 'next_pending' })
})

test('安全帽和安全服可同时选中，合规与违规互斥，保留最后一个有效结论', () => {
  const both = toggleReview(['no_vest'], 'no_helmet')
  assert.deepEqual(both, ['no_helmet', 'no_vest'])
  assert.deepEqual(toggleReview(both, 'no_helmet'), ['no_vest'])
  assert.deepEqual(toggleReview(both, 'compliant'), ['compliant'])
  assert.deepEqual(toggleReview(['compliant'], 'no_vest'), ['no_vest'])
  assert.deepEqual(toggleReview(['compliant'], 'compliant'), ['compliant'])
  assert.deepEqual(toggleReview(['no_vest'], 'no_vest'), ['no_vest'])
  assert.equal(reviewChanged([], null), false)
  assert.equal(reviewChanged(both, review('no_vest', 'no_helmet')), false)
  assert.equal(reviewChanged(['compliant'], review(...both)), true)
})

test('点击立即提交，连续双选使用上一笔返回的版本，同帧其他人员独立保存', async () => {
  const edits = new Map<number, ReviewEdit>([[0, { labels:['no_helmet'], revision:0 }]])
  const calls: unknown[] = []
  const done = flushReviewEdits(edits, async (index, edit) => {
    calls.push([index, edit.labels, edit.revision])
    return { ...review(...edit.labels), revision: edit.revision + 1 }
  }, () => assert.fail('保存不应失败'))
  assert.equal(calls.length, 1)
  edits.set(0, { labels:['no_helmet', 'no_vest'], revision:0 })
  edits.set(1, { labels:['compliant'], revision:3 })
  await done
  assert.deepEqual(calls, [[0,['no_helmet'],0], [0,['no_helmet','no_vest'],1], [1,['compliant'],3]])
  assert.equal(edits.size, 0)
})

test('保存中改判以最后选择为准，取消双选中的一项也会自动保存', async () => {
  const edits = new Map<number, ReviewEdit>([[0, { labels:['compliant'], revision:2 }]])
  const results: ReviewLabel[][] = []
  const done = flushReviewEdits(edits, async (_, edit) => {
    results.push(edit.labels)
    return { ...review(...edit.labels), revision: edit.revision + 1 }
  }, () => assert.fail('保存不应失败'))
  edits.set(0, { labels:['no_helmet','no_vest'], revision:2 })
  edits.set(0, { labels:['no_vest'], revision:2 })
  await done
  assert.deepEqual(results, [['compliant'], ['no_vest']])
})

test('版本冲突不覆盖他人的修改，不影响其他人员保存', async () => {
  const edits = new Map<number, ReviewEdit>([[0, { labels:['no_vest'], revision:0 }], [1, { labels:['compliant'], revision:0 }]])
  const attempts: number[] = []
  const failed: number[] = []
  const done = flushReviewEdits(edits, async (index, edit) => {
    attempts.push(index)
    if (index === 0) throw new ApiError(409, '已修改')
    return review(...edit.labels)
  }, index => failed.push(index))
  edits.set(0, { labels:['compliant'], revision:0 })
  await done
  assert.deepEqual(attempts, [0,1])
  assert.deepEqual(failed, [0])
  assert.equal(edits.size, 0)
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
