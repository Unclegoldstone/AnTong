interface PreviewCallbacks {
  onImage: (url: string, width: number, height: number) => void
  onRetry: (attempt: number) => void
  onFailure: (message: string) => void
}

// Only the selected idle camera owns this preview. Analysis reconnects in the
// backend independently, including when every browser is closed.
export function openCameraPreview(baseUrl: string, streamUrl: string, callbacks: PreviewCallbacks) {
  let socket: WebSocket | undefined
  let timer: ReturnType<typeof setTimeout> | undefined
  let previous = ''
  let attempts = 0
  let paused = false
  let waitingForAck = false
  let closed = false

  function dropImage() {
    if (previous) URL.revokeObjectURL(previous)
    previous = ''
  }

  function detach() {
    clearTimeout(timer)
    const old = socket
    socket = undefined
    waitingForAck = false
    old?.close()
  }

  function retry(current: WebSocket) {
    if (socket !== current || closed) return
    detach()
    dropImage()
    attempts++
    callbacks.onRetry(attempts)
    if (!paused) timer = setTimeout(connect, Math.min(30, 2 ** Math.min(attempts - 1, 5)) * 1000)
  }

  function expectFrame(current: WebSocket) {
    clearTimeout(timer)
    // The backend allows up to 30 seconds for a frame. A silent socket also
    // needs recovery, but a deliberately paused preview has no deadline.
    timer = setTimeout(() => retry(current), 35000)
  }

  function acknowledge() {
    if (!socket || !waitingForAck || paused) return
    waitingForAck = false
    const current = socket
    try {
      current.send(JSON.stringify({ type: 'ack' }))
      expectFrame(current)
    } catch { retry(current) }
  }

  function connect() {
    if (closed || socket || paused) return
    let current: WebSocket
    try {
      const endpoint = new URL(baseUrl.replace(/\/$/, '') + '/api/v1/camera-preview')
      endpoint.protocol = endpoint.protocol === 'https:' ? 'wss:' : 'ws:'
      current = new WebSocket(endpoint.href)
    } catch {
      callbacks.onFailure('后端服务地址无效')
      return
    }
    socket = current
    current.binaryType = 'blob'
    expectFrame(current)
    current.onopen = () => {
      if (socket !== current) return
      try { current.send(JSON.stringify({ url: streamUrl, binary: true })) }
      catch { retry(current) }
    }
    current.onerror = () => retry(current)
    current.onclose = () => retry(current)
    current.onmessage = async event => {
      if (socket !== current) return
      if (typeof event.data === 'string') {
        // Binary preview connections receive JSON only on camera errors.
        retry(current)
        return
      }
      let pending = ''
      try {
        pending = URL.createObjectURL(event.data)
        const image = new Image()
        image.src = pending
        await image.decode()
        if (socket !== current) return
        clearTimeout(timer)
        attempts = 0
        dropImage()
        previous = pending
        pending = ''
        callbacks.onImage(previous, image.naturalWidth, image.naturalHeight)
        waitingForAck = true
        acknowledge()
      } catch { retry(current) }
      finally { if (pending) URL.revokeObjectURL(pending) }
    }
  }

  connect()
  return {
    setPaused(value: boolean) {
      paused = value
      if (closed || paused) return
      if (socket) acknowledge()
      else if (attempts) { clearTimeout(timer); connect() }
    },
    close() {
      closed = true
      detach()
      dropImage()
    },
  }
}
