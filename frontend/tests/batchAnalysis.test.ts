import test from 'node:test'
import assert from 'node:assert/strict'
import { runAnalysisBatch } from '../src/batchAnalysis.ts'

test('批量启动逐路执行，跳过运行中任务，单路失败后继续其他输入源', async () => {
  const calls: string[] = []
  let starting = false
  const result = await runAnalysisBatch(['running', 'offline', 'camera-a', 'camera-b'], async id => {
    assert.equal(starting, false)
    calls.push(id)
    if (id === 'running') return { status: 'skipped' }
    if (id === 'offline') return { status: 'failed', message: '摄像头离线' }
    starting = true
    await new Promise(resolve => setTimeout(resolve, 5))
    starting = false
    return { status: 'done' }
  })
  assert.deepEqual(calls, ['running', 'offline', 'camera-a', 'camera-b'])
  assert.deepEqual(result.done.map(item => item.id), ['camera-a', 'camera-b'])
  assert.equal(result.skipped.length, 1)
  assert.deepEqual(result.failed, [{ id: 'offline', status: 'failed', message: '摄像头离线' }])
})

test('批量结束立即请求所有任务，一路超时不阻塞其他任务收到停止请求', async () => {
  const requested: string[] = []
  let finishSlow!: () => void
  const slow = new Promise<void>(resolve => { finishSlow = resolve })
  const completion = runAnalysisBatch(['slow-camera', 'fast-camera'], async id => {
    requested.push(id)
    if (id === 'slow-camera') await slow
    return { status: 'done' }
  }, true)
  assert.deepEqual(requested, ['slow-camera', 'fast-camera'])
  finishSlow()
  assert.equal((await completion).done.length, 2)
})

test('同一任务只操作一次，异常作为失败汇总而不丢失其他操作结果', async () => {
  const requested: string[] = []
  const result = await runAnalysisBatch(['bad', 'good', 'good'], async id => {
    requested.push(id)
    if (id === 'bad') throw new Error('连接超时')
    return { status: 'done' }
  }, true)
  assert.deepEqual(requested, ['bad', 'good'])
  assert.deepEqual(result.failed, [{ id: 'bad', status: 'failed', message: '连接超时' }])
  assert.equal(result.done.length, 1)
})
