import type { Source } from './types'

export function cameraError(error: unknown): string {
  const name = error instanceof Error ? error.name : ''
  if (name === 'NotAllowedError' || name === 'SecurityError') return '摄像头权限被拒绝，请在浏览器地址栏允许摄像头访问后重试'
  if (name === 'NotFoundError') return '没有检测到本机摄像头，请检查设备连接'
  if (name === 'NotReadableError') return '摄像头无法打开，可能正被其他应用占用'
  if (name === 'OverconstrainedError') return '所选摄像头已不可用，请重新检测'
  return error instanceof Error ? error.message : '摄像头打开失败'
}

export async function localDevices(): Promise<Source[]> {
  if (!navigator.mediaDevices?.enumerateDevices) throw Error('请使用 localhost 或 HTTPS 访问页面，浏览器当前不支持摄像头访问')
  const devices = await navigator.mediaDevices.enumerateDevices()
  return devices.filter(d => d.kind === 'videoinput' && d.deviceId).map((d, i) => ({
    id: `local-${d.deviceId}`, deviceId: d.deviceId, kind: 'camera', online: true,
    name: d.label || `本机摄像头 ${i + 1}`, location: '本机摄像头',
  }))
}

/** 预览和推理共用同一采集流；仅保存一帧，不积压实时图像。 */
export class LocalCapture {
  readonly video = document.createElement('video')
  private canvas = document.createElement('canvas')
  private constructor(readonly stream: MediaStream) {}

  static async open(deviceId?: string): Promise<LocalCapture> {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: {
      ...(deviceId ? { deviceId: { exact: deviceId } } : {}),
      width: { ideal: 1280 }, height: { ideal: 720 },
    } })
    const capture = new LocalCapture(stream)
    try {
      capture.video.muted = true
      capture.video.playsInline = true
      capture.video.srcObject = stream
      await capture.video.play()
      return capture
    } catch (error) { capture.close(); throw error }
  }

  frame(): string {
    if (!this.stream.getVideoTracks().some(t => t.readyState === 'live')) throw Error('摄像头连接已断开，请重新检测')
    if (this.video.readyState < 2 || !this.video.videoWidth) throw Error('摄像头画面尚未就绪，请稍后重试')
    const scale = Math.min(1, 1280 / this.video.videoWidth, 720 / this.video.videoHeight)
    this.canvas.width = Math.round(this.video.videoWidth * scale)
    this.canvas.height = Math.round(this.video.videoHeight * scale)
    this.canvas.getContext('2d')!.drawImage(this.video, 0, 0, this.canvas.width, this.canvas.height)
    return this.canvas.toDataURL('image/jpeg', .82).split(',')[1]!
  }

  close() {
    this.stream.getTracks().forEach(t => t.stop())
    this.video.srcObject = null
  }
}
