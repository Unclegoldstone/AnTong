import type { FramePacket, IncrementOutput, IncrementSnapshot, TaskState } from './types'

// 重新接入后台任务时可能只有上次统计，没有对应画面。不可借用当前视频帧。
export function inspectionView(output?: IncrementOutput, saved?: IncrementSnapshot, taskStatus?: TaskState['status']) {
  const progress = output?.inspection
  const ended = taskStatus === 'finished' || taskStatus === 'error'
  let caption = ''
  if (progress) {
    const { status, collected, expected } = progress
    if (status === 'snapshot') caption = '单图预览 · 不计入着装检测记录'
    else if (status === 'incomplete' || (ended && status === 'collecting')) caption = `检测未完成 · ${collected}/${expected} 帧`
    else if (status === 'collecting') caption = `正在采样 · ${collected}/${expected} 帧`
    else if (status === 'completed') caption = `检测完成 · ${collected}/${expected} 帧`
    else if (!ended) caption = saved || output?.statistics.length ? '等待下次检测' : '等待首次检测'
  }
  let snapshot = saved
  if (saved && output && (
    output.task_id !== saved.output.task_id ||
    (output.sample_timestamp_ms != null && output.sample_timestamp_ms !== saved.output.sample_timestamp_ms) ||
    (output.sampled && output.frame_id !== saved.output.frame_id)
  )) snapshot = undefined
  return { caption, snapshot, statistics: snapshot?.output.statistics ?? output?.statistics ?? [] }
}

// 非采样帧不覆盖快照；每个输入源只保留每个增量最近一张，内存不随时长增长。
export function refreshSnapshots(previous: Record<string, IncrementSnapshot> | undefined, packet: FramePacket, image: string): Record<string, IncrementSnapshot> {
  const snapshots = { ...previous }
  const saved = packet.inspection_snapshot
  if (saved && saved.output.task_id === packet.task_id && saved.output.inspection?.status === 'completed') {
    snapshots[saved.output.increment_id] = {
      image: 'data:image/jpeg;base64,' + saved.image_base64, width: saved.width, height: saved.height,
      capturedAt: saved.output.sampled_at || packet.updated_at,
      mediaTime: (saved.output.sample_media_timestamp_ms ?? saved.output.timestamp_ms) / 1000,
      cycle: saved.output.cycle_index || 1, output: saved.output,
    }
  }
  for (const output of packet.outputs || [packet.output]) {
    if (output.inspection && snapshots[output.increment_id]?.cycle !== (packet.cycle_index || 1)) {
      delete snapshots[output.increment_id]
    }
    if (output.sampled === false) continue
    snapshots[output.increment_id] = {
      image, width: packet.width, height: packet.height,
      capturedAt: output.sampled_at || packet.updated_at,
      mediaTime: (output.sample_media_timestamp_ms ?? packet.media_timestamp_ms ?? packet.timestamp_ms) / 1000,
      cycle: packet.cycle_index || 1,
      output: JSON.parse(JSON.stringify(output)),
    }
  }
  return snapshots
}
