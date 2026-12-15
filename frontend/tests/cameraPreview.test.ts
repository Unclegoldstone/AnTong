import test from 'node:test'
import assert from 'node:assert/strict'
import { openCameraPreview } from '../src/cameraPreview.ts'

class FakeSocket {
  onerror?: () => void
  onclose?: () => void
  onopen?: () => void
  onmessage?: (event: {data: string | Blob}) => Promise<void>
  sent: string[] = []
  closed = false
  constructor(url: string) { assert.equal(url, 'ws://localhost:8000/api/v1/camera-preview') }
  send(value: string) { this.sent.push(value) }
  close() { this.closed = true }
}

function fixture(t: import('node:test').TestContext) {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const sockets: FakeSocket[] = []
  const originalWS = Object.getOwnPropertyDescriptor(globalThis, 'WebSocket')
  const originalImage = Object.getOwnPropertyDescriptor(globalThis, 'Image')
  Object.defineProperty(globalThis, 'WebSocket', { configurable: true, value: class extends FakeSocket {
    constructor(url: string) { super(url); sockets.push(this) }
  } })
  Object.defineProperty(globalThis, 'Image', { configurable: true, value: class {
    naturalWidth = 640
    naturalHeight = 360
    async decode() {}
  } })
  const attempts: number[] = []
  const images: number[] = []
  const preview = openCameraPreview('http://localhost:8000/', 'rtsp://camera/test', {
    onRetry: attempt => attempts.push(attempt),
    onImage: (_, width) => images.push(width),
    onFailure: message => assert.fail(message),
  })
  t.after(() => {
    preview.close()
    for (const [key, descriptor] of [['WebSocket', originalWS], ['Image', originalImage]] as const) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor)
      else Reflect.deleteProperty(globalThis, key)
    }
  })
  return { sockets, attempts, images, preview }
}

test('预览断流后仅发起一次重连，成功解码后退避重置，切换输入源取消重试', async t => {
  const { sockets, attempts, images, preview } = fixture(t)
  const first = sockets[0]!
  first.onopen!()
  assert.deepEqual(JSON.parse(first.sent[0]!), { url: 'rtsp://camera/test', binary: true })
  await first.onmessage!({ data: '{"type":"error"}' })
  first.onerror!()
  first.onclose!()
  assert.equal(first.closed, true)
  t.mock.timers.tick(999)
  assert.equal(sockets.length, 1)
  t.mock.timers.tick(1)
  sockets[1]!.onclose!()
  t.mock.timers.tick(1999)
  assert.equal(sockets.length, 2)
  t.mock.timers.tick(1)
  await first.onmessage!({ data: new Blob() })
  assert.deepEqual(images, [])
  await sockets[2]!.onmessage!({ data: new Blob() })
  assert.deepEqual(images, [640])
  assert.equal(JSON.parse(sockets[2]!.sent[0]!).type, 'ack')
  sockets[2]!.onclose!()
  assert.deepEqual(attempts, [1, 2, 1])
  preview.close()
  t.mock.timers.tick(90000)
  assert.equal(sockets.length, 3)
})

test('预览主动暂停期间不判断超时，恢复后对静默连接发起重试', async t => {
  const { sockets, attempts, preview } = fixture(t)
  preview.setPaused(true)
  await sockets[0]!.onmessage!({ data: new Blob() })
  t.mock.timers.tick(90000)
  assert.deepEqual(attempts, [])
  assert.equal(sockets[0]!.sent.length, 0)
  preview.setPaused(false)
  assert.equal(sockets[0]!.sent.length, 1)
  t.mock.timers.tick(35000)
  assert.deepEqual(attempts, [1])
  t.mock.timers.tick(1000)
  assert.equal(sockets.length, 2)
  preview.close()
  sockets[1]!.onclose!()
  t.mock.timers.tick(90000)
  assert.equal(sockets.length, 2)
})
