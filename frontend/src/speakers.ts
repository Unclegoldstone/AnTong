import type { SpeakerSettings } from './types'

export function defaultSpeakerSettings(value?: Partial<SpeakerSettings>): SpeakerSettings {
  return {
    enabled: false, device_id: null, volume: 60,
    helmet_text: '请佩戴安全帽，注意施工安全。',
    vest_text: '请穿好安全服或反光衣，注意施工安全。',
    fire_text: '检测到明火，请现场人员注意并及时处置。',
    smoke_text: '检测到烟雾，请现场人员核查。',
    intrusion_text: '危险区域内有人，请立即离开。',
    ...value,
  }
}

export function speakerIssue(value: SpeakerSettings): string | null {
  if (!value.enabled) return null
  if (!value.device_id) return '请选择该输入源使用的扬声器'
  if (!Number.isInteger(value.volume) || value.volume < 0 || value.volume > 100) return '播报音量必须为0～100'
  if ([value.helmet_text, value.vest_text, value.fire_text, value.smoke_text, value.intrusion_text ?? '危险区域内有人，请立即离开。'].some(text => !text.trim() || text.length > 300)) return '播报文字须为1～300个字符'
  return null
}

export const speakerStatusLabels = {
  queued: '等待播报', speaking: '正在播报', completed: '播报完成', failed: '播报失败', cancelled: '播报已取消',
}
