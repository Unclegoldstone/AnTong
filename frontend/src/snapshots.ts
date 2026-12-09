import type { FramePacket, IncrementSnapshot } from './types'

// 非采样帧不覆盖快照；每个输入源只保留每个增量最近一张，内存不随时长增长。
export function refreshSnapshots(previous: Record<string, IncrementSnapshot> | undefined, packet: FramePacket, image: string): Record<string, IncrementSnapshot> {
  const snapshots = { ...previous }
  for (const output of packet.outputs || [packet.output]) {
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
